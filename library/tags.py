"""Zenefájlok címkéi (tagjei) és műszaki adatai – az infópanelnek és a tagszerkesztőnek."""

from pathlib import Path

import mutagen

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
)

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
