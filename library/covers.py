"""Albumborító keresése a zenefájlok mappájában (cover.jpg stb.)."""

import base64
import os
import re
from functools import lru_cache

import mutagen
from mutagen.flac import Picture
from mutagen.id3 import ID3

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
# előnyben részesített nevek, sorrendben (kis-nagybetű nem számít)
PREFERRED_NAMES = ("cover", "folder", "front", "albumart", "album")
# CD1, Disc 2 stb. almappa: ilyenkor a borító a fölötte lévő mappában is lehet
_DISC_DIR = re.compile(r"^(cd|dis[ck])[\s._-]*\d+\b", re.IGNORECASE)


def _images_in(directory: str) -> dict[str, str]:
    """{kisbetűs fájlnév törzs: teljes út} a mappa képfájljaihoz."""
    found: dict[str, str] = {}
    try:
        entries = sorted(os.scandir(directory), key=lambda e: e.name.lower())
    except OSError:
        return found
    for e in entries:
        stem, ext = os.path.splitext(e.name)
        if e.name.startswith(".") or ext.lower() not in IMAGE_EXTENSIONS:
            continue
        if e.is_file():
            found.setdefault(stem.lower(), e.path)
    return found


def _pick(images: dict[str, str]) -> str | None:
    for name in PREFERRED_NAMES:
        if name in images:
            return images[name]
    # nincs „szokásos” név: ha a mappában egyetlen kép van, az lesz a borító
    if len(images) == 1:
        return next(iter(images.values()))
    return None


@lru_cache(maxsize=None)
def find_cover(directory: str) -> str | None:
    """A mappa borítóképe, vagy None. (Az eredményt megjegyzi; frissítéskor törölni kell.)"""
    cover = _pick(_images_in(directory))
    if cover is None and _DISC_DIR.match(os.path.basename(directory.rstrip("/"))):
        cover = _pick(_images_in(os.path.dirname(directory.rstrip("/"))))
    return cover


def cover_for_track(track_path: str) -> str | None:
    return find_cover(os.path.dirname(track_path))


def _best_picture(pictures) -> bytes | None:
    """Több beágyazott kép közül az első „elülső borító” (3-as típus), különben az első."""
    pictures = list(pictures)
    for pic in pictures:
        if getattr(pic, "type", None) == 3:
            return bytes(pic.data)
    return bytes(pictures[0].data) if pictures else None


@lru_cache(maxsize=128)
def embedded_cover(path: str) -> bytes | None:
    """A zenefájlba ágyazott borító (iTunes: m4a/mp3; FLAC, Ogg is). Nincs -> None."""
    try:
        f = mutagen.File(path)
    except Exception:
        return None
    if f is None:
        return None
    try:
        pictures = getattr(f, "pictures", None)  # FLAC
        if pictures:
            return _best_picture(pictures)
        tags = f.tags
        if tags is None:
            return None
        if isinstance(tags, ID3):  # mp3, wav, aiff
            return _best_picture(tags.getall("APIC"))
        if "covr" in tags:  # m4a / mp4 (iTunes)
            covers = tags["covr"]
            return bytes(covers[0]) if covers else None
        if "metadata_block_picture" in tags:  # ogg vorbis / opus
            pics = [Picture(base64.b64decode(v)) for v in tags["metadata_block_picture"]]
            return _best_picture(pics)
    except Exception:
        return None
    return None


def forget_covers() -> None:
    """Újraolvasás után: a mappák képeit és a beágyazott képeket újra meg kell keresni."""
    find_cover.cache_clear()
    embedded_cover.cache_clear()
