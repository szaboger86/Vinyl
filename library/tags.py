"""Zenefájlok címkéi (tagjei) és műszaki adatai – az infópanelnek és a tagszerkesztőnek."""

from pathlib import Path

import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.id3 import COMM

# a megjelenített / szerkeszthető címkék: (mutagen „easy” kulcs, felirat), ebben a sorrendben
TAG_FIELDS: tuple[tuple[str, str], ...] = (
    ("title", "Cím"),
    ("artist", "Előadó"),
    ("albumartist", "Albumelőadó"),
    ("album", "Album"),
    ("date", "Év"),
    ("tracknumber", "Sorszám"),
    ("discnumber", "Lemez"),
    ("genre", "Műfaj"),
    ("composer", "Szerző"),
    ("comment", "Megjegyzés"),
)
LABELS = dict(TAG_FIELDS)
# több szám együttes szerkesztésénél számonként kell megadni (a többi közös)
PER_TRACK_FIELDS = ("title", "tracknumber")
WRITABLE_SUFFIXES = (".mp3",)  # egyelőre csak MP3 (az MKA-t később)
ID3_VERSION = 3  # ID3v2.3: ezt minden eszköz olvassa (autórádió, TV, UPnP-szerverek)


# az EasyID3 alapból nem ismeri a megjegyzést. A szabványos helye a COMM-keret; néhány program
# (pl. az ffmpeg) „TXXX:comment” keretbe írja – olvasáskor azt is figyelembe vesszük, íráskor
# a szabványos COMM-ba kerül, és a régi TXXX-példány törlődik (ne maradjon két eltérő érték).
def _txxx_comments(id3):
    return [f for f in id3.getall("TXXX") if f.desc.casefold() == "comment"]


def _comment_get(id3, _key):
    values = [str(t) for f in id3.getall("COMM") if not f.desc for t in f.text]
    return values or [str(t) for f in _txxx_comments(id3) for t in f.text]


def _comment_set(id3, _key, values):
    _comment_delete(id3, _key)
    id3.add(COMM(encoding=3, lang="eng", desc="", text=[str(v) for v in values]))


def _comment_delete(id3, _key):
    id3.delall("COMM")
    for f in _txxx_comments(id3):
        id3.delall(f.HashKey)


if "comment" not in EasyID3.valid_keys:
    EasyID3.RegisterKey("comment", _comment_get, _comment_set, _comment_delete)

CHANNEL_NAMES = {1: "mono", 2: "sztereó", 6: "5.1", 8: "7.1"}


def read_tags(path: str) -> dict[str, str]:
    """A fájl címkéi (kulcs -> érték; több érték „; ”-vel összefűzve). Ha nem olvasható: {}."""
    try:
        f = mutagen.File(path, easy=True)
    except Exception:
        return {}
    if f is None or not f.tags:
        return {}
    out = {}
    for key, _label in TAG_FIELDS:
        try:
            values = f.tags.get(key)
        except Exception:
            values = None
        if values:
            out[key] = "; ".join(str(v).strip() for v in values if str(v).strip())
    return {k: v for k, v in out.items() if v}


def is_writable(path: str) -> bool:
    return Path(path).suffix.lower() in WRITABLE_SUFFIXES


def write_tags(path: str, changes: dict[str, str]) -> None:
    """A megadott címkék beírása a fájlba (üres érték = a címke törlése). Csak MP3, ID3v2.3.

    Hibánál kivételt dob (OSError, mutagen.MutagenError, ValueError)."""
    if not is_writable(path):
        raise ValueError(f"Ez a formátum még nem írható: {Path(path).suffix}")
    f = mutagen.File(path, easy=True)
    if f is None:
        raise ValueError("A fájl nem olvasható zenefájlként")
    if f.tags is None:
        f.add_tags()
    for key, value in changes.items():
        value = value.strip()
        if value:
            f.tags[key] = [value]
        elif key in f.tags:
            del f.tags[key]
    f.save(v2_version=ID3_VERSION)


def read_tech(path: str) -> list[tuple[str, str]]:
    """Műszaki adatok: formátum, bitráta, mintavétel, bitmélység, csatornák, fájlméret."""
    p = Path(path)
    rows = [("Formátum", p.suffix.lstrip(".").upper())]
    try:
        f = mutagen.File(path)
    except Exception:
        f = None
    info = getattr(f, "info", None)
    if info is not None:
        bitrate = getattr(info, "bitrate", 0)
        if bitrate:
            rows.append(("Bitráta", f"{round(bitrate / 1000)} kbps"))
        rate = getattr(info, "sample_rate", 0)
        bits = getattr(info, "bits_per_sample", 0)
        if rate:
            khz = f"{rate / 1000:g}".replace(".", ",")
            rows.append(("Mintavétel", f"{khz} kHz" + (f" / {bits} bit" if bits else "")))
        channels = getattr(info, "channels", 0)
        if channels:
            rows.append(("Csatornák", CHANNEL_NAMES.get(channels, f"{channels} csatorna")))
    try:
        size = p.stat().st_size
        rows.append(("Méret", f"{size / 1024 / 1024:.1f} MB".replace(".", ",")))
    except OSError:
        pass
    return rows
