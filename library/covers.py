"""Album- és előadóborító keresése a zenefájlok mappáiban (cover.jpg, cover_artist.jpg)."""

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
ARTIST_COVER_NAME = "cover_artist"
# CD1, Disc 2 stb. almappa: ilyenkor a borító a fölötte lévő mappában is lehet
_DISC_DIR = re.compile(r"^(cd|dis[ck])[\s._-]*\d+\b", re.IGNORECASE)


@lru_cache(maxsize=4096)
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
    # az előadókép nem albumborító, még ha az az egyetlen kép a mappában
    images = {k: v for k, v in images.items() if k != ARTIST_COVER_NAME}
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


def album_dir(track_path: str) -> str:
    """Az album mappája: a szám mappája, CD1/Disc 2 almappánál a fölötte lévő (közös) mappa."""
    directory = os.path.dirname(track_path)
    if _DISC_DIR.match(os.path.basename(directory)):
        return os.path.dirname(directory)
    return directory


def find_artist_cover(directories: list[str], roots: list[str]) -> str | None:
    """Előadókép (cover_artist.jpg): az előadó albummappáiban és az azok fölötti mappákban
    keresi, de legfeljebb a felvett gyökérmappáig (azt már nem nézi: az nem egy előadóé)."""
    roots = [r.rstrip("/") for r in roots]
    for directory in directories:
        current = directory.rstrip("/")
        for _ in range(3):
            inside = any(current.startswith(r + "/") for r in roots)
            if not inside:  # elértük a gyökeret (vagy kiléptünk a tárból)
                break
            found = _images_in(current).get(ARTIST_COVER_NAME)
            if found:
                return found
            current = os.path.dirname(current)
    return None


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
    _images_in.cache_clear()
    embedded_cover.cache_clear()
